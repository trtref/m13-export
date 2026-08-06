#pragma once

#include <array>
#include <cstdint>

namespace jihad::runtime {

// Phase-1 vocabulary skeleton for m13.flight-event-plan.v1.
//
// This is not a loader and not a board payload contract. It exists so the
// Python/TypeScript/C++ mirrors agree on the closed event/predicate vocabulary
// before a later BoardEventBindingPackage maps logical events to real HAL
// endpoints.

inline constexpr const char* kFlightEventPlanSchemaVersion =
    "m13.flight-event-plan.v1";
inline constexpr const char* kBoardEventBindingSchemaVersion =
    "m13.board-event-binding-package.v1";

inline constexpr std::uint8_t kMaxFlightEventPlanEvents = 32U;
inline constexpr std::uint8_t kMaxFlightEventPlanPredicatesPerEvent = 8U;
inline constexpr std::uint8_t kMaxFlightEventPlanDependenciesPerEvent = 8U;
inline constexpr std::uint8_t kMaxFlightEventPlanParameterBoundsPerEvent = 16U;

enum class FlightEventType : std::uint8_t {
    SeparateStage = 0U,
    IgniteStage = 1U,
    FirePyro = 2U,
    DeployDevice = 3U,
};

enum class FlightEventPredicateKind : std::uint8_t {
    FlightPhaseEntered = 0U,
    ElapsedSinceEvent = 1U,
    GncFact = 2U,
    SensorFact = 3U,
    OperatorRelease = 4U,
};

enum class FlightEventAckMode : std::uint8_t {
    Required = 0U,
    NotExpected = 1U,
};

enum class FlightEventRefusalPolicy : std::uint8_t {
    FailClosed = 0U,
    HoldAndReport = 1U,
};

inline constexpr std::array<const char*, 4U> kFlightEventTypeWireNames = {
    "separate_stage",
    "ignite_stage",
    "fire_pyro",
    "deploy_device",
};

inline constexpr std::array<const char*, 5U> kFlightEventPredicateWireNames = {
    "flight_phase_entered",
    "elapsed_since_event",
    "gnc_fact",
    "sensor_fact",
    "operator_release",
};

}  // namespace jihad::runtime
