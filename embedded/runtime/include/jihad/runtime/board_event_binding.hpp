#pragma once

#include <array>
#include <cstddef>
#include <cstdint>

namespace jihad::runtime {

// Phase-4 bounded mirror for m13.board-event-binding-package.v1. The actual
// event dispatcher is BoardEventCoordinator; this header keeps only closed
// vocabulary and fixed-size package limits.

inline constexpr const char* kBoardEventBindingSchemaVersion =
    "m13.board-event-binding-package.v1";

inline constexpr std::uint8_t kMaxBoardEventBindings = 64U;
inline constexpr std::uint8_t kMaxBoardEventPredicatesPerBinding = 8U;
inline constexpr std::uint8_t kMaxBoardEventDependenciesPerBinding = 8U;
inline constexpr std::size_t kBoardEventIdBytes = 48U;
inline constexpr std::size_t kBoardEventEndpointIdBytes = 96U;

enum class BoardEventType : std::uint8_t {
    SeparateStage = 0U,
    IgniteStage = 1U,
    FirePyro = 2U,
    DeployDevice = 3U,
};

enum class BoardEventEndpointRole : std::uint8_t {
    Pyro = 0U,
    PropulsionInterface = 1U,
    Motor = 2U,
};

enum class BoardEventContinuityPolicy : std::uint8_t {
    Required = 0U,
    NotRequired = 1U,
};

enum class BoardEventAcknowledgementPolicy : std::uint8_t {
    Required = 0U,
    NotExpected = 1U,
};

enum class BoardEventRefusalPolicy : std::uint8_t {
    FailClosed = 0U,
    HoldAndReport = 1U,
};

inline constexpr std::array<const char*, 4U> kBoardEventTypeWireNames = {
    "separate_stage",
    "ignite_stage",
    "fire_pyro",
    "deploy_device",
};

inline constexpr std::array<const char*, 3U> kBoardEventEndpointRoleWireNames = {
    "pyro",
    "propulsion-interface",
    "motor",
};

inline constexpr std::array<const char*, 2U> kBoardEventContinuityWireNames = {
    "required",
    "not_required",
};

inline constexpr std::array<const char*, 2U> kBoardEventAcknowledgementWireNames = {
    "required",
    "not_expected",
};

inline constexpr std::array<const char*, 2U> kBoardEventRefusalWireNames = {
    "fail_closed",
    "hold_and_report",
};

}  // namespace jihad::runtime
