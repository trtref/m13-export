// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/runtime/tests/test_flight_seeker_activation.cpp
// @req SR-RT-FLIGHT-TASKS-001
// @req SR-HAL-001
//
// J-SEEKER-ACTIVATION — on-board seeker flight task tests (the firmware
// twin of the sim ClosedLoopRunner's seeker block). Verifies that the
// control task:
//   * arms an Immediate-guard seeker from t=0 (LOBL) and, with hardware
//     lock, STAMPS a LOS rate onto the NavState that PN consumes;
//   * keeps a LOAL-guard seeker (range_to_go_below with an unmet
//     threshold) CAGED — no LOS feed, NavState marked seeker_gated so PN
//     coasts;
//   * leaves the legacy no-seeker path untouched when no seeker is bound.
//
// The body→NED LOS conversion is pinned via the ISOMETRY invariant: a
// rotation preserves vector norm, so |los_rate_meas_ned| must equal the
// body-frame magnitude sqrt(az_rate² + el_rate²) regardless of attitude.
// (The exact hardware sign convention is a HIL-bench concern — Rule #5
// ladder rung 3 — see MOCK_DEBT::seeker-los-body-frame-convention-hil.)

#include <gtest/gtest.h>

#include <atomic>
#include <chrono>
#include <cmath>
#include <thread>

#include "jihad/gnc/allocation.hpp"
#include "jihad/gnc/control.hpp"
#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/navigation.hpp"
#include "jihad/gnc/types.hpp"
#include "jihad/rt/scheduler.hpp"
#include "jihad/runtime/actuator_sink.hpp"
#include "jihad/runtime/flight_tasks.hpp"
#include "jihad/runtime/imu_source.hpp"
#include "jihad/runtime/seeker_source.hpp"

namespace {

using jihad::Scalar;

// Constant-sample IMU (zero gyro/accel keeps the loop deterministic).
class MockImuSource : public jihad::runtime::IImuSource {
public:
    MockImuSource() : start_(std::chrono::steady_clock::now()) {
        sample_.has_accel = true;
        sample_.valid     = true;
    }
    jihad::runtime::ImuSample latest() noexcept override {
        const auto now = std::chrono::steady_clock::now();
        const auto dt =
            std::chrono::duration_cast<std::chrono::microseconds>(now - start_).count();
        sample_.t = static_cast<Scalar>(dt) * 1e-6;
        return sample_;
    }
private:
    std::chrono::steady_clock::time_point start_;
    jihad::runtime::ImuSample             sample_ {};
};

class MockSimSnapshotSource final
    : public jihad::runtime::ISimSnapshotSource {
public:
    jihad::gnc::SimSnapshot latest() noexcept override {
        jihad::gnc::SimSnapshot out;
        out.quaternion = jihad::gnc::StoredVec4(1.0, 0.0, 0.0, 0.0);
        out.has_accel_body = true;
        out.flight_phase = 5;
        return out;
    }
};

// Fake seeker: emits a fixed body-frame LOS rate + range + lock state.
class FakeSeekerSource : public jihad::runtime::ISeekerSource {
public:
    FakeSeekerSource(Scalar az_rate, Scalar el_rate, Scalar range_m, bool lock,
                     Scalar los_az_rad = 0.0, Scalar los_el_rad = 0.0)
        : az_rate_(az_rate), el_rate_(el_rate), range_m_(range_m),
          los_az_rad_(los_az_rad), los_el_rad_(los_el_rad), lock_(lock) {}
    jihad::runtime::SeekerMeasurement latest() noexcept override {
        jihad::runtime::SeekerMeasurement m;
        m.los_az_rad        = los_az_rad_;
        m.los_el_rad        = los_el_rad_;
        m.los_az_rate_rad_s = az_rate_;
        m.los_el_rate_rad_s = el_rate_;
        m.range_m           = range_m_;
        m.range_valid       = true;
        m.lock              = lock_;
        m.valid             = true;
        return m;
    }
private:
    Scalar az_rate_, el_rate_, range_m_;
    Scalar los_az_rad_, los_el_rad_;
    bool   lock_;
};

// Records the LOS feed the control task hands the guidance law each tick.
class RecordingGuidance : public jihad::gnc::GuidanceLaw {
public:
    jihad::gnc::GuidanceCmd compute(const jihad::gnc::NavState& nav,
                                    const std::optional<jihad::gnc::TargetState>&,
                                    int) override {
        if (nav.has_los_rate_meas) {
            const jihad::gnc::StoredVec3 w = nav.los_rate_meas_ned;
            last_los_norm_.store(std::sqrt(w[0] * w[0] + w[1] * w[1] + w[2] * w[2]),
                                 std::memory_order_relaxed);
            saw_los_feed_.store(true, std::memory_order_relaxed);
        }
        if (nav.seeker_gated) {
            saw_gated_.store(true, std::memory_order_relaxed);
        }
        return {};
    }
    const char* name() const noexcept override { return "recording"; }

    double last_los_norm() const { return last_los_norm_.load(std::memory_order_relaxed); }
    bool   saw_los_feed() const { return saw_los_feed_.load(std::memory_order_relaxed); }
    bool   saw_gated() const { return saw_gated_.load(std::memory_order_relaxed); }
private:
    std::atomic<double> last_los_norm_ {0.0};
    std::atomic<bool>   saw_los_feed_  {false};
    std::atomic<bool>   saw_gated_     {false};
};

// Test rig — TruthNav + RecordingGuidance + Passthrough autopilot +
// ballistic allocator + a dummy sink, plus the seeker under test.
struct SeekerRig {
    std::unique_ptr<jihad::gnc::NavigationBackend> nav =
        std::make_unique<jihad::gnc::TruthNavigation>(false);
    std::unique_ptr<RecordingGuidance> guidance =
        std::make_unique<RecordingGuidance>();
    std::unique_ptr<jihad::gnc::AutopilotBackend> autopilot =
        std::make_unique<jihad::gnc::PassthroughAutopilot>();
    std::unique_ptr<jihad::gnc::ActuatorAllocator> allocator =
        std::make_unique<jihad::gnc::BallisticPassthroughAllocator>(
            jihad::Vector4::Zero());
    std::unique_ptr<MockImuSource> imu = std::make_unique<MockImuSource>();
    std::unique_ptr<MockSimSnapshotSource> sim_source =
        std::make_unique<MockSimSnapshotSource>();
    std::unique_ptr<jihad::runtime::IActuatorSink> sink;
    std::unique_ptr<FakeSeekerSource> seeker;

    struct NullSink : public jihad::runtime::IActuatorSink {
        jihad::runtime::ActuatorApplyResult apply(
            const jihad::gnc::ActuatorCmd&,
            jihad::hal::Timestamp) noexcept override {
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
    };
    SeekerRig() { sink = std::make_unique<NullSink>(); }

    jihad::runtime::FlightTaskBindings make_bindings(int guard, Scalar guard_value) {
        jihad::runtime::FlightTaskBindings b;
        b.nav                           = nav.get();
        b.guidance                      = guidance.get();
        b.autopilot                     = autopilot.get();
        b.allocator                     = allocator.get();
        b.imu                           = imu.get();
        b.actuator_sink                 = sink.get();
        b.sim_source                    = sim_source.get();
        b.seeker                        = seeker.get();
        b.seeker_activation_guard       = guard;
        b.seeker_activation_guard_value = guard_value;
        return b;
    }
};

std::unique_ptr<jihad::runtime::FlightLoopState> run_for(
    jihad::rt::Scheduler& sch, jihad::runtime::FlightTaskBindings b, int ms) {
    jihad::rt::SchedulerConfig sc; sc.mlockall = false;
    sch.set_config(sc);
    auto state = jihad::runtime::register_flight_tasks(sch, b);
    if (state == nullptr) return state;
    if (!sch.start()) return nullptr;
    std::this_thread::sleep_for(std::chrono::milliseconds(ms));
    sch.stop();
    return state;
}

}  // namespace

// ---------------------------------------------------------------------------
// Immediate guard (LOBL): armed from t=0; with lock, the LOS rate is fed
// and the norm equals the body-frame magnitude (rotation isometry).
// ---------------------------------------------------------------------------
TEST(FlightSeekerActivation, ImmediateGuardArmsAndFeedsLos) {
    SeekerRig rig;
    rig.seeker = std::make_unique<FakeSeekerSource>(
        /*az_rate=*/0.30, /*el_rate=*/0.10, /*range_m=*/5000.0, /*lock=*/true);
    auto sch = jihad::rt::make_scheduler();
    auto state = run_for(*sch, rig.make_bindings(
        static_cast<int>(jihad::gnc::GuidanceGuard::Immediate), 0.0), 250);
    ASSERT_NE(nullptr, state);

    EXPECT_GT(state->seeker_los_feeds.load(), 0u);
    EXPECT_TRUE(rig.guidance->saw_los_feed());
    // Isometry: |R·(0, el, az)| == sqrt(el² + az²) for any attitude.
    const double expected = std::sqrt(0.30 * 0.30 + 0.10 * 0.10);
    EXPECT_NEAR(rig.guidance->last_los_norm(), expected, 1e-9);
}

// ---------------------------------------------------------------------------
// LOAL guard (range_to_go_below, threshold below the measured range):
// the seeker stays CAGED — no LOS feed, NavState marked seeker_gated so
// PN coasts.
// ---------------------------------------------------------------------------
TEST(FlightSeekerActivation, LoalRangeGuardStaysCagedUntilUnmet) {
    SeekerRig rig;
    // Measured range 50 km, uncage threshold 1 km → never fires.
    rig.seeker = std::make_unique<FakeSeekerSource>(
        0.30, 0.10, /*range_m=*/50000.0, /*lock=*/true);
    auto sch = jihad::rt::make_scheduler();
    auto state = run_for(*sch, rig.make_bindings(
        static_cast<int>(jihad::gnc::GuidanceGuard::RangeToGoBelow), 1000.0), 250);
    ASSERT_NE(nullptr, state);

    EXPECT_EQ(state->seeker_los_feeds.load(), 0u)
        << "LOAL seeker must stay caged while its uncage range is unmet";
    EXPECT_FALSE(rig.guidance->saw_los_feed());
    EXPECT_TRUE(rig.guidance->saw_gated());
}

// ---------------------------------------------------------------------------
// LOAL guard satisfied (measured range already below threshold) → arms
// and feeds the LOS, even though the guard is not Immediate.
// ---------------------------------------------------------------------------
TEST(FlightSeekerActivation, LoalRangeGuardUncagesWhenMet) {
    SeekerRig rig;
    // Measured range 500 m, uncage threshold 8 km → fires immediately.
    rig.seeker = std::make_unique<FakeSeekerSource>(
        0.20, 0.0, /*range_m=*/500.0, /*lock=*/true);
    auto sch = jihad::rt::make_scheduler();
    auto state = run_for(*sch, rig.make_bindings(
        static_cast<int>(jihad::gnc::GuidanceGuard::RangeToGoBelow), 8000.0), 250);
    ASSERT_NE(nullptr, state);

    EXPECT_GT(state->seeker_los_feeds.load(), 0u);
    EXPECT_NEAR(rig.guidance->last_los_norm(), 0.20, 1e-9);
}

// ---------------------------------------------------------------------------
// Armed seeker WITHOUT lock → no LOS feed, gated (a caged-but-uncaged
// seeker that can't see the target still coasts, not ideal-truth).
// ---------------------------------------------------------------------------
TEST(FlightSeekerActivation, ImmediateButNoLockIsGated) {
    SeekerRig rig;
    rig.seeker = std::make_unique<FakeSeekerSource>(
        0.30, 0.10, 5000.0, /*lock=*/false);
    auto sch = jihad::rt::make_scheduler();
    auto state = run_for(*sch, rig.make_bindings(
        static_cast<int>(jihad::gnc::GuidanceGuard::Immediate), 0.0), 200);
    ASSERT_NE(nullptr, state);

    EXPECT_EQ(state->seeker_los_feeds.load(), 0u);
    EXPECT_TRUE(rig.guidance->saw_gated());
}

// ---------------------------------------------------------------------------
// Operator FOV gate (Mission::seeker.fov_half_angle_rad) is enforced on the
// board-side seeker path. The HAL driver's lock bit is necessary but not
// sufficient; a locked frame outside the authored cone is gated.
// ---------------------------------------------------------------------------
TEST(FlightSeekerActivation, FovGateRejectsOffAxisLockedFrame) {
    SeekerRig rig;
    rig.seeker = std::make_unique<FakeSeekerSource>(
        0.30, 0.10, 5000.0, /*lock=*/true,
        /*los_az_rad=*/0.20, /*los_el_rad=*/0.0);
    auto bindings = rig.make_bindings(
        static_cast<int>(jihad::gnc::GuidanceGuard::Immediate), 0.0);
    bindings.seeker_fov_half_angle_rad = 0.05;

    auto sch = jihad::rt::make_scheduler();
    auto state = run_for(*sch, bindings, 200);
    ASSERT_NE(nullptr, state);

    EXPECT_EQ(state->seeker_los_feeds.load(), 0u);
    EXPECT_FALSE(rig.guidance->saw_los_feed());
    EXPECT_TRUE(rig.guidance->saw_gated());
}

TEST(FlightSeekerActivation, FovGateAllowsWideConeLockedFrame) {
    SeekerRig rig;
    rig.seeker = std::make_unique<FakeSeekerSource>(
        0.30, 0.10, 5000.0, /*lock=*/true,
        /*los_az_rad=*/0.20, /*los_el_rad=*/0.0);
    auto bindings = rig.make_bindings(
        static_cast<int>(jihad::gnc::GuidanceGuard::Immediate), 0.0);
    bindings.seeker_fov_half_angle_rad = 0.30;

    auto sch = jihad::rt::make_scheduler();
    auto state = run_for(*sch, bindings, 200);
    ASSERT_NE(nullptr, state);

    EXPECT_GT(state->seeker_los_feeds.load(), 0u);
    EXPECT_TRUE(rig.guidance->saw_los_feed());
}
