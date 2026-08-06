// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-FLIGHT-EVENT-001

#include "jihad/runtime/board_event_coordinator.hpp"

#include <gtest/gtest.h>

namespace {

using jihad::dynamics::FlightPhase;
using jihad::runtime::BoardEventAcknowledgementPolicy;
using jihad::runtime::BoardEventCommand;
using jihad::runtime::BoardEventContinuityPolicy;
using jihad::runtime::BoardEventCoordinator;
using jihad::runtime::BoardEventEndpointRole;
using jihad::runtime::BoardEventPredicateKind;
using jihad::runtime::BoardEventRefusalPolicy;
using jihad::runtime::BoardEventRuntimeBinding;
using jihad::runtime::BoardEventRuntimeFacts;
using jihad::runtime::BoardEventRuntimePackage;
using jihad::runtime::BoardEventRuntimeStatus;
using jihad::runtime::BoardEventSensorFact;
using jihad::runtime::BoardEventType;
using jihad::runtime::IBoardEventHal;

class RecordingEventHal final : public IBoardEventHal {
public:
    bool endpoint_ready(std::uint8_t endpoint_index) const noexcept override {
        return endpoint_index < ready_count && ready[endpoint_index];
    }

    bool continuity_ok(std::uint8_t endpoint_index) const noexcept override {
        return endpoint_index < continuity_count && continuity[endpoint_index];
    }

    bool acknowledgement_received(
        std::uint8_t endpoint_index) const noexcept override {
        return endpoint_index < acknowledgement_count &&
               acknowledgement[endpoint_index];
    }

    bool dispatch(const BoardEventCommand& command) noexcept override {
        if (!accept_dispatch) return false;
        last = command;
        dispatch_count += 1U;
        return true;
    }

    bool ready[4] = {true, true, true, true};
    bool continuity[4] = {true, true, true, true};
    bool acknowledgement[4] = {false, false, false, false};
    std::uint8_t ready_count = 4U;
    std::uint8_t continuity_count = 4U;
    std::uint8_t acknowledgement_count = 4U;
    bool accept_dispatch = true;
    std::uint32_t dispatch_count = 0U;
    BoardEventCommand last{};
};

BoardEventRuntimeFacts facts(
    double now_s,
    FlightPhase phase,
    bool released = true) {
    BoardEventRuntimeFacts out{};
    out.now_s = now_s;
    out.operator_release = released;
    out.phase_status.phase = phase;
    out.phase_status.phase_start_time_s = 0.0;
    return out;
}

BoardEventRuntimePackage two_event_package() {
    BoardEventRuntimePackage package{};
    package.present = true;
    package.event_count = 2U;

    BoardEventRuntimeBinding& ignite = package.events[0];
    ignite.event_type = BoardEventType::IgniteStage;
    ignite.endpoint_role = BoardEventEndpointRole::PropulsionInterface;
    ignite.endpoint_index = 0U;
    ignite.acknowledgement = BoardEventAcknowledgementPolicy::Required;
    ignite.continuity = BoardEventContinuityPolicy::Required;
    ignite.refusal_policy = BoardEventRefusalPolicy::FailClosed;
    ignite.timeout_s = 1.0;
    ignite.max_attempts = 1U;
    ignite.predicate_count = 2U;
    ignite.predicates[0].kind = BoardEventPredicateKind::OperatorRelease;
    ignite.predicates[1].kind = BoardEventPredicateKind::FlightPhaseEntered;
    ignite.predicates[1].phase = FlightPhase::Launch;
    ignite.predicates[1].dwell_s = 0.1;

    BoardEventRuntimeBinding& separate = package.events[1];
    separate.event_type = BoardEventType::SeparateStage;
    separate.endpoint_role = BoardEventEndpointRole::Pyro;
    separate.endpoint_index = 1U;
    separate.acknowledgement = BoardEventAcknowledgementPolicy::NotExpected;
    separate.continuity = BoardEventContinuityPolicy::Required;
    separate.refusal_policy = BoardEventRefusalPolicy::FailClosed;
    separate.timeout_s = 1.0;
    separate.max_attempts = 1U;
    separate.dependency_count = 1U;
    separate.dependencies[0] = 0U;
    separate.predicate_count = 2U;
    separate.predicates[0].kind = BoardEventPredicateKind::ElapsedSinceEvent;
    separate.predicates[0].reference_event_index = 0U;
    separate.predicates[0].min_elapsed_s = 0.5;
    separate.predicates[1].kind = BoardEventPredicateKind::SensorFact;
    separate.predicates[1].fact_index =
        static_cast<std::uint8_t>(BoardEventSensorFact::SeparationConfirmed);
    return package;
}

}  // namespace

TEST(BoardEventCoordinator, RejectsAbsentOrMalformedPackage) {
    BoardEventCoordinator coordinator;
    BoardEventRuntimePackage missing{};
    EXPECT_FALSE(coordinator.configure(missing));
    EXPECT_EQ(coordinator.status(), BoardEventRuntimeStatus::PackageInvalid);

    BoardEventRuntimePackage malformed{};
    malformed.present = true;
    malformed.event_count = 1U;
    malformed.events[0].max_attempts = 1U;
    malformed.events[0].timeout_s = 1.0;
    malformed.events[0].predicate_count = 0U;
    EXPECT_FALSE(coordinator.configure(malformed));
}

TEST(BoardEventCoordinator, HoldsUntilAllPredicatesAreTrue) {
    BoardEventCoordinator coordinator;
    ASSERT_TRUE(coordinator.configure(two_event_package()));
    RecordingEventHal hal;

    EXPECT_EQ(coordinator.tick(facts(0.05, FlightPhase::Launch), hal),
              BoardEventRuntimeStatus::Ok);
    EXPECT_EQ(hal.dispatch_count, 0U);

    EXPECT_EQ(coordinator.tick(facts(0.11, FlightPhase::Launch), hal),
              BoardEventRuntimeStatus::Ok);
    EXPECT_EQ(hal.dispatch_count, 1U);
    EXPECT_EQ(hal.last.event_type, BoardEventType::IgniteStage);
    EXPECT_TRUE(coordinator.event_snapshot(0U).waiting_ack);
}

TEST(BoardEventCoordinator, DependenciesAndElapsedEventGateLaterEvents) {
    BoardEventCoordinator coordinator;
    ASSERT_TRUE(coordinator.configure(two_event_package()));
    RecordingEventHal hal;

    EXPECT_EQ(coordinator.tick(facts(0.2, FlightPhase::Launch), hal),
              BoardEventRuntimeStatus::Ok);
    ASSERT_EQ(hal.dispatch_count, 1U);
    ASSERT_TRUE(coordinator.acknowledge_event(0U, 0.3));

    auto early = facts(0.7, FlightPhase::Launch);
    early.sensor_fact_bits =
        1UL << static_cast<std::uint8_t>(
            BoardEventSensorFact::SeparationConfirmed);
    EXPECT_EQ(coordinator.tick(early, hal), BoardEventRuntimeStatus::Ok);
    EXPECT_EQ(hal.dispatch_count, 1U);

    auto eligible = early;
    eligible.now_s = 0.81;
    EXPECT_EQ(coordinator.tick(eligible, hal), BoardEventRuntimeStatus::Ok);
    EXPECT_EQ(hal.dispatch_count, 2U);
    EXPECT_EQ(hal.last.event_type, BoardEventType::SeparateStage);
    EXPECT_TRUE(coordinator.event_snapshot(1U).completed);
}

TEST(BoardEventCoordinator, HardwareAcknowledgementCompletesEvent) {
    BoardEventCoordinator coordinator;
    ASSERT_TRUE(coordinator.configure(two_event_package()));
    RecordingEventHal hal;

    EXPECT_EQ(coordinator.tick(facts(0.2, FlightPhase::Launch), hal),
              BoardEventRuntimeStatus::Ok);
    EXPECT_TRUE(coordinator.event_snapshot(0U).waiting_ack);
    EXPECT_FALSE(coordinator.event_snapshot(0U).completed);

    hal.acknowledgement[0] = true;
    EXPECT_EQ(coordinator.tick(facts(0.25, FlightPhase::Launch), hal),
              BoardEventRuntimeStatus::Ok);
    EXPECT_FALSE(coordinator.event_snapshot(0U).waiting_ack);
    EXPECT_TRUE(coordinator.event_snapshot(0U).completed);
    EXPECT_EQ(hal.dispatch_count, 1U);
}

TEST(BoardEventCoordinator, EventIsOneShotAfterCompletion) {
    BoardEventCoordinator coordinator;
    ASSERT_TRUE(coordinator.configure(two_event_package()));
    RecordingEventHal hal;

    EXPECT_EQ(coordinator.tick(facts(0.2, FlightPhase::Launch), hal),
              BoardEventRuntimeStatus::Ok);
    ASSERT_TRUE(coordinator.acknowledge_event(0U, 0.21));
    auto eligible = facts(1.0, FlightPhase::Launch);
    eligible.sensor_fact_bits =
        1UL << static_cast<std::uint8_t>(
            BoardEventSensorFact::SeparationConfirmed);
    EXPECT_EQ(coordinator.tick(eligible, hal), BoardEventRuntimeStatus::Ok);
    EXPECT_EQ(coordinator.tick(eligible, hal), BoardEventRuntimeStatus::Ok);
    EXPECT_EQ(hal.dispatch_count, 2U);
}

TEST(BoardEventCoordinator, FailsClosedOnEndpointAndContinuityProblems) {
    BoardEventCoordinator coordinator;
    ASSERT_TRUE(coordinator.configure(two_event_package()));
    RecordingEventHal hal;
    hal.ready[0] = false;
    EXPECT_EQ(coordinator.tick(facts(0.2, FlightPhase::Launch), hal),
              BoardEventRuntimeStatus::RefusedFailClosed);
    EXPECT_TRUE(coordinator.event_snapshot(0U).refused);

    ASSERT_TRUE(coordinator.configure(two_event_package()));
    hal.ready[0] = true;
    hal.continuity[0] = false;
    EXPECT_EQ(coordinator.tick(facts(0.2, FlightPhase::Launch), hal),
              BoardEventRuntimeStatus::RefusedFailClosed);
}

TEST(BoardEventCoordinator, FailsClosedOnAckTimeoutAndTimeRegression) {
    BoardEventCoordinator coordinator;
    ASSERT_TRUE(coordinator.configure(two_event_package()));
    RecordingEventHal hal;
    EXPECT_EQ(coordinator.tick(facts(0.2, FlightPhase::Launch), hal),
              BoardEventRuntimeStatus::Ok);
    EXPECT_EQ(coordinator.tick(facts(1.21, FlightPhase::Launch), hal),
              BoardEventRuntimeStatus::RefusedFailClosed);

    ASSERT_TRUE(coordinator.configure(two_event_package()));
    EXPECT_EQ(coordinator.tick(facts(2.0, FlightPhase::Launch), hal),
              BoardEventRuntimeStatus::Ok);
    EXPECT_EQ(coordinator.tick(facts(1.9, FlightPhase::Launch), hal),
              BoardEventRuntimeStatus::TimeRegressed);
}
