// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

#include "jihad/runtime/board_event_coordinator.hpp"

namespace jihad::runtime {

namespace {
constexpr BoardEventSnapshot kEmptySnapshot{};
}

bool board_event_fact_bit(std::uint32_t bits, std::uint8_t index) noexcept {
    return index < 32U && ((bits & (1UL << index)) != 0U);
}

bool BoardEventCoordinator::valid_package_(
    const BoardEventRuntimePackage& package) const noexcept {
    if (!package.present || package.event_count == 0U ||
        package.event_count > kMaxBoardEventBindings) {
        return false;
    }
    for (std::uint8_t event_index = 0U; event_index < package.event_count;
         ++event_index) {
        const BoardEventRuntimeBinding& event = package.events[event_index];
        if (event.max_attempts == 0U || event.max_attempts > 3U ||
            event.timeout_s <= 0.0 ||
            event.predicate_count == 0U ||
            event.predicate_count > kMaxBoardEventPredicatesPerBinding ||
            event.dependency_count > kMaxBoardEventDependenciesPerBinding) {
            return false;
        }
        for (std::uint8_t dependency_index = 0U;
             dependency_index < event.dependency_count; ++dependency_index) {
            if (event.dependencies[dependency_index] >= event_index) {
                return false;
            }
        }
        for (std::uint8_t predicate_index = 0U;
             predicate_index < event.predicate_count; ++predicate_index) {
            const BoardEventPredicate& predicate =
                event.predicates[predicate_index];
            if (predicate.kind == BoardEventPredicateKind::ElapsedSinceEvent &&
                predicate.reference_event_index >= event_index) {
                return false;
            }
            if ((predicate.kind == BoardEventPredicateKind::FlightPhaseEntered ||
                 predicate.kind == BoardEventPredicateKind::SensorFact) &&
                predicate.dwell_s < 0.0) {
                return false;
            }
            if (predicate.kind == BoardEventPredicateKind::ElapsedSinceEvent &&
                predicate.min_elapsed_s <= 0.0) {
                return false;
            }
        }
    }
    return true;
}

bool BoardEventCoordinator::configure(
    const BoardEventRuntimePackage& package) noexcept {
    reset();
    if (!valid_package_(package)) {
        status_ = BoardEventRuntimeStatus::PackageInvalid;
        return false;
    }
    package_ = package;
    status_ = BoardEventRuntimeStatus::Ok;
    return true;
}

void BoardEventCoordinator::reset() noexcept {
    package_ = BoardEventRuntimePackage{};
    for (BoardEventSnapshot& snapshot : snapshots_) {
        snapshot = BoardEventSnapshot{};
    }
    for (auto& row : predicate_true_since_) {
        for (double& value : row) {
            value = 0.0;
        }
    }
    for (auto& row : predicate_true_seen_) {
        for (bool& value : row) {
            value = false;
        }
    }
    status_ = BoardEventRuntimeStatus::PackageMissing;
    last_tick_s_ = 0.0;
    has_tick_ = false;
}

const BoardEventSnapshot& BoardEventCoordinator::event_snapshot(
    std::uint8_t event_index) const noexcept {
    if (event_index >= package_.event_count) {
        return kEmptySnapshot;
    }
    return snapshots_[event_index];
}

bool BoardEventCoordinator::predicate_satisfied_(
    std::uint8_t event_index,
    std::uint8_t predicate_index,
    const BoardEventPredicate& predicate,
    const BoardEventRuntimeFacts& facts) noexcept {
    switch (predicate.kind) {
        case BoardEventPredicateKind::FlightPhaseEntered:
            return facts.phase_status.phase == predicate.phase &&
                   facts.now_s - facts.phase_status.phase_start_time_s >=
                       predicate.dwell_s;
        case BoardEventPredicateKind::ElapsedSinceEvent: {
            const BoardEventSnapshot& prior =
                snapshots_[predicate.reference_event_index];
            return prior.completed &&
                   facts.now_s - prior.completed_at_s >= predicate.min_elapsed_s;
        }
        case BoardEventPredicateKind::GncFact:
            return board_event_fact_bit(facts.gnc_fact_bits, predicate.fact_index);
        case BoardEventPredicateKind::SensorFact: {
            const bool raw =
                board_event_fact_bit(facts.sensor_fact_bits, predicate.fact_index);
            if (!raw) {
                predicate_true_seen_[event_index][predicate_index] = false;
                predicate_true_since_[event_index][predicate_index] = 0.0;
                return false;
            }
            if (!predicate_true_seen_[event_index][predicate_index]) {
                predicate_true_seen_[event_index][predicate_index] = true;
                predicate_true_since_[event_index][predicate_index] = facts.now_s;
            }
            return facts.now_s -
                       predicate_true_since_[event_index][predicate_index] >=
                   predicate.dwell_s;
        }
        case BoardEventPredicateKind::OperatorRelease:
            return facts.operator_release;
    }
    return false;
}

bool BoardEventCoordinator::event_eligible_(
    std::uint8_t event_index,
    const BoardEventRuntimeFacts& facts) noexcept {
    const BoardEventRuntimeBinding& event = package_.events[event_index];
    for (std::uint8_t dependency_index = 0U;
         dependency_index < event.dependency_count; ++dependency_index) {
        if (!snapshots_[event.dependencies[dependency_index]].completed) {
            return false;
        }
    }
    for (std::uint8_t predicate_index = 0U;
         predicate_index < event.predicate_count; ++predicate_index) {
        if (!predicate_satisfied_(
                event_index, predicate_index,
                event.predicates[predicate_index], facts)) {
            return false;
        }
    }
    return true;
}

BoardEventRuntimeStatus BoardEventCoordinator::refuse_(
    std::uint8_t event_index,
    BoardEventRuntimeStatus reason) noexcept {
    BoardEventSnapshot& snapshot = snapshots_[event_index];
    snapshot.status = reason;
    if (package_.events[event_index].refusal_policy ==
        BoardEventRefusalPolicy::FailClosed) {
        snapshot.refused = true;
        status_ = BoardEventRuntimeStatus::RefusedFailClosed;
        return status_;
    }
    status_ = reason;
    return status_;
}

void BoardEventCoordinator::complete_event_(
    std::uint8_t event_index,
    double now_s) noexcept {
    BoardEventSnapshot& snapshot = snapshots_[event_index];
    snapshot.waiting_ack = false;
    snapshot.completed = true;
    snapshot.completed_at_s = now_s;
    snapshot.status = BoardEventRuntimeStatus::Ok;
}

BoardEventRuntimeStatus BoardEventCoordinator::tick(
    const BoardEventRuntimeFacts& facts,
    IBoardEventHal& hal) noexcept {
    hal.service(facts.now_s);
    if (!package_.present) {
        status_ = BoardEventRuntimeStatus::PackageMissing;
        return status_;
    }
    if (has_tick_ && facts.now_s < last_tick_s_) {
        status_ = BoardEventRuntimeStatus::TimeRegressed;
        return status_;
    }
    has_tick_ = true;
    last_tick_s_ = facts.now_s;

    for (std::uint8_t event_index = 0U; event_index < package_.event_count;
         ++event_index) {
        BoardEventSnapshot& snapshot = snapshots_[event_index];
        const BoardEventRuntimeBinding& event = package_.events[event_index];
        if (snapshot.completed || snapshot.refused) {
            continue;
        }
        if (snapshot.waiting_ack) {
            if (hal.acknowledgement_received(event.endpoint_index)) {
                complete_event_(event_index, facts.now_s);
                status_ = BoardEventRuntimeStatus::Ok;
                continue;
            }
            if (facts.now_s - snapshot.dispatched_at_s > event.timeout_s) {
                return refuse_(event_index,
                               BoardEventRuntimeStatus::AcknowledgementTimeout);
            }
            continue;
        }
        if (!event_eligible_(event_index, facts)) {
            continue;
        }
        if (!hal.endpoint_ready(event.endpoint_index)) {
            return refuse_(event_index, BoardEventRuntimeStatus::EndpointNotReady);
        }
        if (event.continuity == BoardEventContinuityPolicy::Required &&
            !hal.continuity_ok(event.endpoint_index)) {
            return refuse_(event_index, BoardEventRuntimeStatus::ContinuityFailed);
        }
        if (snapshot.attempts >= event.max_attempts) {
            return refuse_(event_index, BoardEventRuntimeStatus::AttemptsExhausted);
        }
        BoardEventCommand command{};
        command.event_index = event_index;
        command.event_type = event.event_type;
        command.endpoint_role = event.endpoint_role;
        command.endpoint_index = event.endpoint_index;
        command.attempt = static_cast<std::uint8_t>(snapshot.attempts + 1U);
        command.command_time_s = facts.now_s;
        snapshot.attempts = command.attempt;
        if (!hal.dispatch(command)) {
            return refuse_(event_index, BoardEventRuntimeStatus::DispatchRejected);
        }
        snapshot.dispatched = true;
        snapshot.dispatched_at_s = facts.now_s;
        snapshot.status = BoardEventRuntimeStatus::Ok;
        if (event.acknowledgement == BoardEventAcknowledgementPolicy::Required) {
            snapshot.waiting_ack = true;
        } else {
            complete_event_(event_index, facts.now_s);
        }
        status_ = BoardEventRuntimeStatus::Ok;
        return status_;
    }
    status_ = BoardEventRuntimeStatus::Ok;
    return status_;
}

bool BoardEventCoordinator::acknowledge_event(
    std::uint8_t event_index,
    double now_s) noexcept {
    if (event_index >= package_.event_count) {
        return false;
    }
    BoardEventSnapshot& snapshot = snapshots_[event_index];
    if (!snapshot.waiting_ack || snapshot.refused || snapshot.completed ||
        now_s < snapshot.dispatched_at_s) {
        return false;
    }
    complete_event_(event_index, now_s);
    return true;
}

}  // namespace jihad::runtime
