// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/board_event_coordinator.hpp
// @req SR-FLIGHT-EVENT-001
//
// Bounded consumer for BoardEventBindingPackage v1. This layer owns only
// event dispatch policy after GNC: predicate/dependency checks, endpoint
// readiness, continuity, acknowledgement, retry, and fail-closed refusal.
// It does not parse vehicle design, simulation scenario, mission target, or
// GNC laws.

#pragma once

#include <array>
#include <cstddef>
#include <cstdint>

#include "jihad/dynamics/flight_phase.hpp"
#include "jihad/runtime/board_event_binding.hpp"

namespace jihad::runtime {

enum class BoardEventRuntimeStatus : std::uint8_t {
    Ok = 0U,
    PackageMissing = 1U,
    PackageInvalid = 2U,
    EndpointNotReady = 3U,
    ContinuityFailed = 4U,
    DispatchRejected = 5U,
    AcknowledgementTimeout = 6U,
    AttemptsExhausted = 7U,
    RefusedFailClosed = 8U,
    TimeRegressed = 9U,
};

enum class BoardEventPredicateKind : std::uint8_t {
    FlightPhaseEntered = 0U,
    ElapsedSinceEvent = 1U,
    GncFact = 2U,
    SensorFact = 3U,
    OperatorRelease = 4U,
};

enum class BoardEventGncFact : std::uint8_t {
    GuidanceReady = 0U,
    TargetTrackValid = 1U,
    SeekerLockValid = 2U,
    NavigationSolutionValid = 3U,
};

enum class BoardEventSensorFact : std::uint8_t {
    ContinuityOk = 0U,
    SeparationConfirmed = 1U,
    IgnitionConfirmed = 2U,
    DeploymentConfirmed = 3U,
};

struct BoardEventPredicate {
    BoardEventPredicateKind kind = BoardEventPredicateKind::OperatorRelease;
    dynamics::FlightPhase phase = dynamics::FlightPhase::SafeOnPad;
    double dwell_s = 0.0;
    std::uint8_t reference_event_index = 0U;
    double min_elapsed_s = 0.0;
    std::uint8_t fact_index = 0U;
};

struct BoardEventRuntimeBinding {
    char event_id[kBoardEventIdBytes] = {};
    char board_endpoint_id[kBoardEventEndpointIdBytes] = {};
    char driver_id[kBoardEventEndpointIdBytes] = {};
    char transport[kBoardEventEndpointIdBytes] = {};
    BoardEventType event_type = BoardEventType::FirePyro;
    BoardEventEndpointRole endpoint_role = BoardEventEndpointRole::Pyro;
    std::uint8_t endpoint_index = 0U;
    BoardEventContinuityPolicy continuity = BoardEventContinuityPolicy::Required;
    BoardEventAcknowledgementPolicy acknowledgement =
        BoardEventAcknowledgementPolicy::Required;
    BoardEventRefusalPolicy refusal_policy = BoardEventRefusalPolicy::FailClosed;
    double timeout_s = 1.0;
    std::uint8_t max_attempts = 1U;
    std::uint8_t predicate_count = 0U;
    std::array<BoardEventPredicate, kMaxBoardEventPredicatesPerBinding>
        predicates{};
    std::uint8_t dependency_count = 0U;
    std::array<std::uint8_t, kMaxBoardEventDependenciesPerBinding>
        dependencies{};
};

struct BoardEventRuntimePackage {
    bool present = false;
    std::uint8_t event_count = 0U;
    std::array<BoardEventRuntimeBinding, kMaxBoardEventBindings> events{};
};

struct BoardEventRuntimeFacts {
    double now_s = 0.0;
    dynamics::FlightPhaseStatus phase_status{};
    bool operator_release = false;
    std::uint32_t gnc_fact_bits = 0U;
    std::uint32_t sensor_fact_bits = 0U;
};

struct BoardEventCommand {
    std::uint8_t event_index = 0U;
    BoardEventType event_type = BoardEventType::FirePyro;
    BoardEventEndpointRole endpoint_role = BoardEventEndpointRole::Pyro;
    std::uint8_t endpoint_index = 0U;
    std::uint8_t attempt = 0U;
    double command_time_s = 0.0;
};

struct BoardEventSnapshot {
    bool dispatched = false;
    bool completed = false;
    bool waiting_ack = false;
    bool refused = false;
    std::uint8_t attempts = 0U;
    BoardEventRuntimeStatus status = BoardEventRuntimeStatus::Ok;
    double dispatched_at_s = 0.0;
    double completed_at_s = 0.0;
};

class IBoardEventHal {
public:
    virtual ~IBoardEventHal() = default;
    virtual void service(double /*now_s*/) noexcept {}
    virtual bool endpoint_ready(std::uint8_t endpoint_index) const noexcept = 0;
    virtual bool continuity_ok(std::uint8_t endpoint_index) const noexcept = 0;
    virtual bool dispatch(const BoardEventCommand& command) noexcept = 0;
    virtual bool acknowledgement_received(
        std::uint8_t endpoint_index) const noexcept = 0;
};

class BoardEventCoordinator {
public:
    bool configure(const BoardEventRuntimePackage& package) noexcept;
    void reset() noexcept;

    BoardEventRuntimeStatus tick(
        const BoardEventRuntimeFacts& facts,
        IBoardEventHal& hal) noexcept;

    bool acknowledge_event(std::uint8_t event_index, double now_s) noexcept;

    BoardEventRuntimeStatus status() const noexcept { return status_; }
    const BoardEventSnapshot& event_snapshot(std::uint8_t event_index) const noexcept;
    std::uint8_t event_count() const noexcept { return package_.event_count; }

private:
    bool valid_package_(const BoardEventRuntimePackage& package) const noexcept;
    bool predicate_satisfied_(
        std::uint8_t event_index,
        std::uint8_t predicate_index,
        const BoardEventPredicate& predicate,
        const BoardEventRuntimeFacts& facts) noexcept;
    bool event_eligible_(
        std::uint8_t event_index,
        const BoardEventRuntimeFacts& facts) noexcept;
    void complete_event_(std::uint8_t event_index, double now_s) noexcept;
    BoardEventRuntimeStatus refuse_(
        std::uint8_t event_index,
        BoardEventRuntimeStatus reason) noexcept;

    BoardEventRuntimePackage package_{};
    std::array<BoardEventSnapshot, kMaxBoardEventBindings> snapshots_{};
    std::array<std::array<double, kMaxBoardEventPredicatesPerBinding>,
               kMaxBoardEventBindings> predicate_true_since_{};
    std::array<std::array<bool, kMaxBoardEventPredicatesPerBinding>,
               kMaxBoardEventBindings> predicate_true_seen_{};
    BoardEventRuntimeStatus status_ = BoardEventRuntimeStatus::PackageMissing;
    double last_tick_s_ = 0.0;
    bool has_tick_ = false;
};

bool board_event_fact_bit(std::uint32_t bits, std::uint8_t index) noexcept;

}  // namespace jihad::runtime
