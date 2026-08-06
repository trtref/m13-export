// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/firmware/hardware_configuration_runtime.hpp
// @req SR-DEP-001
// @req SR-HARDWARE-CONFIG-MATERIALIZATION-001
#pragma once

#include <cstddef>
#include <cstdint>

namespace jihad::firmware {

inline constexpr std::size_t kHardwareConfigurationMaxIdBytes = 128U;
inline constexpr std::size_t kHardwareConfigurationMaxInstanceIdBytes = 96U;
inline constexpr std::size_t kHardwareConfigurationMaxComponents = 256U;
inline constexpr std::size_t kHardwareConfigurationMaxAssignments = 512U;
inline constexpr std::size_t kHardwareConfigurationMaxPinsPerAssignment = 64U;
inline constexpr std::size_t kHardwareConfigurationMaxManifestBytes = 262144U;

// Non-owning tables backed entirely by generated, static storage.  Reading the
// active manifest performs no allocation and has deterministic constant cost.
struct HardwareConfigurationStringTable final {
    const char* const* values;
    std::size_t count;
};

struct HardwareConfigurationActuatorChannelBinding final {
    std::uint8_t logical_index;
    std::uint8_t physical_channel;
    const char* actuator_id;
};

struct HardwareConfigurationActuatorChannelTable final {
    const HardwareConfigurationActuatorChannelBinding* values;
    std::size_t count;
};

// One authored connection exactly as consumed by a board BSP. Optional
// values are represented by nullptr; no field owns storage. Pin aliases are
// BSP/catalog values rather than canonical IDs, so they retain their exact
// spelling for a fail-closed comparison at boot.
struct HardwareConfigurationAssignmentView final {
    const char* component_instance_id;
    const char* driver_id;
    const char* board_endpoint_id;
    const char* transport;
    const char* bus_instance;
    const char* address_or_node;
    const char* application_protocol_id;
    const char* power_rail_id;
    const char* connector_id;
    HardwareConfigurationStringTable pin_aliases;
    HardwareConfigurationActuatorChannelTable actuator_channels{nullptr, 0U};
};

struct HardwareConfigurationAssignmentTable final {
    const HardwareConfigurationAssignmentView* values;
    std::size_t count;
};

struct HardwareConfigurationManifestView final {
    bool available;
    const char* configuration_id;
    std::uint32_t configuration_version;
    const char* configuration_sha256;
    const char* catalog_snapshot_sha256;
    const char* topology_fingerprint;
    const char* board_component_id;
    const char* board_profile;
    const char* manifest_json;
    std::size_t manifest_json_size;
    HardwareConfigurationStringTable component_ids;
    HardwareConfigurationStringTable driver_ids;
    HardwareConfigurationStringTable protocol_ids;
    HardwareConfigurationStringTable endpoint_ids;
    HardwareConfigurationAssignmentTable assignments;
    // Closed build intent. Kept last so handwritten test fixtures that omit
    // the additive fields retain the conservative flight default.
    const char* configuration_purpose{"flight"};
    // Nullable for board families without revision-specific hardware. A BSP
    // with variants compares this authored claim with physical detection.
    const char* board_variant_id{nullptr};
};

enum class HardwareConfigurationTable : std::uint8_t {
    None = 0U,
    Components,
    Drivers,
    Protocols,
    Endpoints,
    Assignments,
    AssignmentPins,
};

enum class HardwareConfigurationValidationCode : std::uint8_t {
    Ready = 0U,
    NoGeneratedConfiguration,
    GeneratedConfigurationUnavailable,
    NullRequiredField,
    InvalidConfigurationId,
    InvalidConfigurationVersion,
    InvalidDigest,
    InvalidBoardId,
    BoardMismatch,
    ProfileMismatch,
    InvalidPurpose,
    PurposeMismatch,
    InvalidBoardVariant,
    InvalidManifestPayload,
    TableTooLarge,
    NullTable,
    InvalidIdentifier,
    NonCanonicalTableOrder,
    EndpointBoardMismatch,
    InvalidAssignment,
    AssignmentSetMismatch,
};

struct HardwareConfigurationValidationResult final {
    HardwareConfigurationValidationCode code;
    HardwareConfigurationTable table;
    std::size_t index;

    bool is_ready() const noexcept {
        return code == HardwareConfigurationValidationCode::Ready;
    }

    bool is_usable() const noexcept { return is_ready(); }
};

// Static board truth used to prove that an authored assignment maps to the
// exact bus/address/CS/pins that the concrete driver will open. A nullptr
// optional value means the board requires that value to be absent.
struct HardwareConfigurationAssignmentSpec final {
    const char* driver_id;
    const char* board_endpoint_id;
    const char* transport;
    const char* bus_instance;
    const char* address_or_node;
    const char* application_protocol_id;
    HardwareConfigurationStringTable pin_aliases;
};

enum class HardwareConfigurationAssignmentMatch : std::uint8_t {
    Matched = 0U,
    NotSelected,
    TupleMismatch,
    InvalidConfiguration,
};

// Immutable, allocation-free selection over one validated generated manifest.
// A missing or invalid manifest selects nothing and keeps arming fail-closed.
class HardwareConfigurationSelection final {
public:
    HardwareConfigurationSelection(
        const HardwareConfigurationManifestView* manifest,
        HardwareConfigurationValidationResult validation) noexcept;

    const HardwareConfigurationValidationResult& validation() const noexcept {
        return validation_;
    }

    bool is_authored() const noexcept { return validation_.is_ready(); }
    bool is_usable() const noexcept { return validation_.is_usable(); }

    bool selects_component(const char* component_id) const noexcept;
    bool selects_driver(const char* driver_id) const noexcept;
    bool selects_protocol(const char* protocol_id) const noexcept;
    bool selects_endpoint(const char* endpoint_id) const noexcept;
    bool selects_driver_endpoint(const char* driver_id,
                                 const char* endpoint_id) const noexcept;
    const HardwareConfigurationAssignmentView* assignment_for_endpoint(
        const char* endpoint_id) const noexcept;
    bool copy_component_instance_id(const char* endpoint_id,
                                    char* destination,
                                    std::size_t destination_size) const noexcept;
    HardwareConfigurationAssignmentMatch match_assignment(
        const HardwareConfigurationAssignmentSpec& spec) const noexcept;
    bool all_authored_assignments_consumed(
        const HardwareConfigurationAssignmentSpec* const* supported_specs,
        std::size_t supported_spec_count) const noexcept;

private:
    const HardwareConfigurationManifestView* manifest_;
    HardwareConfigurationValidationResult validation_;
};

// Returns an explicit unavailable record when the optional CMake materialized
// source was not supplied; callers never receive a silent all-zero identity.
const HardwareConfigurationManifestView& active_hardware_configuration() noexcept;
bool hardware_configuration_available() noexcept;

// Validate an explicitly supplied generated view. `available=false` is invalid.
// The expected board uses the canonical `board/<id>` namespace.
HardwareConfigurationSelection resolve_hardware_configuration(
    const HardwareConfigurationManifestView& manifest,
    const char* expected_board_id,
    const char* expected_board_profile,
    const char* expected_configuration_purpose = "flight") noexcept;

// Resolve the CMake materialization. A build without a generated configuration
// remains unusable and cannot select statically-wired BSP defaults.
HardwareConfigurationSelection active_hardware_configuration_selection(
    const char* expected_board_id,
    const char* expected_board_profile,
    const char* expected_configuration_purpose = "flight") noexcept;

}  // namespace jihad::firmware
